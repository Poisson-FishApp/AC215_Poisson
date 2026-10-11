# Poisson
Fishing species identification and regulations guidance

**Authors:** Emily Weng, Katelyn Power, & Adriana Manjon

## Scope and Objectives: 
- An application that combines image detection with location and date specificregulation lookup to help anglers rapidly determine whether a caught fish should be released, can legally be kept, or requires further verification.
- Build fish identifying model based on a pretrained image-classification model and fine-tune it on the fish-species dataset.  
- The project will focus on a pilot set of common marine fish species and a limited number of states or water bodies to allow us to build and evaluate an end-to-end system without attempting to model every fish species or regulation in the United States.  

### Scalability
- Although the initial prototype will cover a limited number of species and locations, the system will be designed so that additional species and jurisdictions can be added without rebuilding the entire application.
- Regulations can be stored separately in a structured database, so regulatory information to be updated independently of the image model. 
- User feedback can also be used for further training. The system will be built to accommodate multiple users at once. 


### Model input:
- National fishing regulations data
    - **Source:** [U.S. National Code of Federal Regulations](https://www.ecfr.gov/reader-aids/ecfr-developer-resources/rest-api-interactive-documentation)
- Image of a fish to be identified
- Current date and location


### Model output:
The app returns one of three outcomes:
1. Release
2. Legal to keep
3. Cannot confirm. Model 

The model should report uncertainty honestly. 


## Evaluation Strategy
- We will evaluate the application based on whether our model outperforms an online chatbot with the same input.  
- The regulation component will be treated separately from the image classifier. Once the species are identified, return size regulation or release suggestion based on user input for location and time. 
